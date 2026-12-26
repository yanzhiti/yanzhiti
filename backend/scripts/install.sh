#!/usr/bin/env bash
# YanZhiTi Installer
# Usage: curl -fsSL <url>/install.sh | bash
#    or: bash install.sh [--version X.Y.Z] [--from-source]
#
# Installs YanZhiTi into ~/.yanzhiti with a uv-managed Python environment.
# Users do NOT need Python pre-installed — uv handles everything.
set -euo pipefail

# ── Colors ────────────────────────────────────────────────────────────────────
if [ -t 1 ]; then
    BOLD="\033[1m"
    GREEN="\033[0;32m"
    YELLOW="\033[0;33m"
    RED="\033[0;31m"
    RESET="\033[0m"
else
    BOLD="" GREEN="" YELLOW="" RED="" RESET=""
fi

info()  { printf "${GREEN}[yanzhiti]${RESET} %s\n" "$*"; }
warn()  { printf "${YELLOW}[yanzhiti]${RESET} %s\n" "$*"; }
error() { printf "${RED}[yanzhiti]${RESET} %s\n" "$*" >&2; }
die()   { error "$@"; exit 1; }

# ── Defaults ──────────────────────────────────────────────────────────────────
YANZHITI_HOME="${YANZHITI_HOME:-$HOME/.yanzhiti}"
YANZHITI_VENV="$YANZHITI_HOME/venv"
YANZHITI_BIN="$YANZHITI_HOME/bin"
PYTHON_VERSION="3.12"
YANZHITI_REPO="https://github.com/agentscope-ai/YanZhiTi.git"

# New: Intelligent selection of PyPI source (automatically using Alibaba Cloud mirror for domestic users, and official source for overseas users)
choose_pypi_mirror() {
    # Test the connectivity of the official PyPI source (timeout 3 seconds, no output)
    if curl -s --connect-timeout 3 https://pypi.org/simple/ > /dev/null 2>&1; then
        echo "https://pypi.org/simple/"
        info "Using official PyPI source (network is good)" >&2
    else
        echo "https://mirrors.aliyun.com/pypi/simple/"
        info "Using Aliyun PyPI mirror (official source is unreachable)" >&2
    fi
}
PYPI_MIRROR=$(choose_pypi_mirror)

# New: Automatically clear old virtual environments and skip interactive prompts
export UV_VENV_CLEAR=1




VERSION=""
FROM_SOURCE=false
SOURCE_DIR=""
EXTRAS=""
PRERELEASE=false

# ── Parse args ────────────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
    case "$1" in
        --version)
            VERSION="$2"; shift 2 ;;
        --from-source)
            FROM_SOURCE=true
            # Accept optional path argument (next arg that doesn't start with --)
            if [[ $# -ge 2 && "$2" != --* ]]; then
                SOURCE_DIR="$(cd "$2" && pwd)" || die "Directory not found: $2"
                shift
            fi
            shift ;;
        --extras)
            EXTRAS="$2"; shift 2 ;;
        --prerelease)
            PRERELEASE=true; shift ;;
        -h|--help)
            cat <<EOF
YanZhiTi Installer

Usage: bash install.sh [OPTIONS]

Options:
  --version <VER>       Install a specific version (e.g. 0.0.2)
  --from-source [DIR]   Install from source. If DIR is given, use that local
                        directory; otherwise clone from GitHub.
  --extras <EXTRAS>     Comma-separated optional extras to install
                        (e.g. dev, whisper)
  --prerelease          Install the latest PyPI release, including pre-releases
  -h, --help            Show this help

Environment:
  YANZHITI_HOME        Installation directory (default: ~/.yanzhiti)
EOF
            exit 0 ;;
        *)
            die "Unknown option: $1 (try --help)" ;;
    esac
done

# ── OS check ──────────────────────────────────────────────────────────────────
OS="$(uname -s)"
case "$OS" in
    Linux|Darwin) ;;
    *) die "Unsupported OS: $OS. This installer supports Linux and macOS only." ;;
esac

printf "${GREEN}[yanzhiti]${RESET} Installing YanZhiTi into ${BOLD}%s${RESET}\n" "$YANZHITI_HOME"

# ── Step 1: Ensure uv is available ───────────────────────────────────────────
ensure_uv() {
    if command -v uv &>/dev/null; then
        info "uv found: $(command -v uv)"
        return
    fi

    # Check common install locations not yet on PATH
    for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$candidate" ]; then
            export PATH="$(dirname "$candidate"):$PATH"
            info "uv found: $candidate"
            return
        fi
    done

    info "Installing uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh

    # Source the env file uv's installer creates, or add common paths
    if [ -f "$HOME/.local/bin/env" ]; then
        # shellcheck disable=SC1091
        . "$HOME/.local/bin/env"
    fi
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

    command -v uv &>/dev/null || die "Failed to install uv. Please install it manually: https://docs.astral.sh/uv/"
    info "uv installed successfully"
}

ensure_uv

# ── Step 2: Create / update virtual environment ──────────────────────────────
if [ -d "$YANZHITI_VENV" ]; then
    info "Existing environment found, upgrading..."
else
    info "Creating Python $PYTHON_VERSION environment..."
fi

uv venv "$YANZHITI_VENV" --python "$PYTHON_VERSION" --quiet

# Verify the venv was created
[ -x "$YANZHITI_VENV/bin/python" ] || die "Failed to create virtual environment"
info "Python environment ready ($("$YANZHITI_VENV/bin/python" --version))"

# ── Step 3: Install YanZhiTi ────────────────────────────────────────────────────
# Build extras suffix: "" or "[dev,whisper]"
EXTRAS_SUFFIX=""
if [ -n "$EXTRAS" ]; then
    EXTRAS_SUFFIX="[$EXTRAS]"
fi

## Ensure console frontend assets are in src/yanzhiti/console/ for source installs.
## Sets _CONSOLE_COPIED=1 if we populated the directory (so we can clean up).
_CONSOLE_COPIED=0
_CONSOLE_AVAILABLE=0
prepare_console() {
    local repo_dir="$1"
    local console_src="$repo_dir/console/dist"
    local console_dest="$repo_dir/src/yanzhiti/console"

    # Already populated
    if [ -f "$console_dest/index.html" ]; then
        _CONSOLE_AVAILABLE=1
        return
    fi

    # Copy pre-built assets if available (e.g. developer already ran npm build)
    if [ -d "$console_src" ] && [ -f "$console_src/index.html" ]; then
        info "Copying console frontend assets..."
        mkdir -p "$console_dest"
        cp -R "$console_src/"* "$console_dest/"
        _CONSOLE_COPIED=1
        _CONSOLE_AVAILABLE=1
        return
    fi

    # Try to build if npm is available
    if [ ! -f "$repo_dir/console/package.json" ]; then
        warn "Console source not found — the web UI won't be available."
        return
    fi

    if ! command -v npm &>/dev/null; then
        warn "npm not found — skipping console frontend build."
        warn "Install Node.js from https://nodejs.org/ then re-run this installer,"
        warn "or run 'cd console && npm ci && npm run build' manually."
        return
    fi

    info "Building console frontend (npm ci && npm run build)..."
    (cd "$repo_dir/console" && npm ci && npm run build)
    if [ -f "$console_src/index.html" ]; then
        mkdir -p "$console_dest"
        cp -R "$console_src/"* "$console_dest/"
        _CONSOLE_COPIED=1
        _CONSOLE_AVAILABLE=1
        info "Console frontend built successfully"
        return
    fi

    warn "Console build completed but index.html not found — the web UI won't be available."
}

## Remove console assets we copied into the source tree.
cleanup_console() {
    local repo_dir="$1"
    if [ "$_CONSOLE_COPIED" = 1 ]; then
        rm -rf "$repo_dir/src/yanzhiti/console/"*
    fi
}

## Ensure docs are available in src/yanzhiti/docs/ for source installs.
_DOCS_COPIED=0
prepare_docs() {
    local repo_dir="$1"
    local docs_src="$repo_dir/website/public/docs"
    local docs_dest="$repo_dir/src/yanzhiti/docs"

    if [ -d "$docs_dest" ] && ls "$docs_dest"/*.md >/dev/null 2>&1; then
        return
    fi

    if [ -d "$docs_src" ] && ls "$docs_src"/*.md >/dev/null 2>&1; then
        mkdir -p "$docs_dest"
        cp "$docs_src/"*.md "$docs_dest/"
        _DOCS_COPIED=1
    fi
}

cleanup_docs() {
    local repo_dir="$1"
    if [ "$_DOCS_COPIED" = 1 ]; then
        rm -rf "$repo_dir/src/yanzhiti/docs"
    fi
}

if [ "$FROM_SOURCE" = true ]; then
    if [ -n "$SOURCE_DIR" ]; then
        info "Installing YanZhiTi from local source: $SOURCE_DIR"
        prepare_console "$SOURCE_DIR"
        prepare_docs "$SOURCE_DIR"
        info "Installing package from source..."
        uv pip install "${SOURCE_DIR}${EXTRAS_SUFFIX}" --python "$YANZHITI_VENV/bin/python" --index-url "$PYPI_MIRROR"
        cleanup_console "$SOURCE_DIR"
        cleanup_docs "$SOURCE_DIR"
    else
        info "Installing YanZhiTi from source (GitHub)..."
        CLONE_DIR="$(mktemp -d)"
        trap 'rm -rf "$CLONE_DIR"' EXIT
        git clone --depth 1 "$YANZHITI_REPO" "$CLONE_DIR"
        prepare_console "$CLONE_DIR"
        prepare_docs "$CLONE_DIR"
        info "Installing package from source..."
        uv pip install "${CLONE_DIR}${EXTRAS_SUFFIX}" --python "$YANZHITI_VENV/bin/python" --index-url "$PYPI_MIRROR"
        # CLONE_DIR is cleaned up by trap; no need for cleanup_console/cleanup_docs
    fi
else
    PACKAGE="yanzhiti"
    if [ -n "$VERSION" ]; then
        PACKAGE="yanzhiti==$VERSION"
    fi

    PRERELEASE_ARGS=()
    if [ "$PRERELEASE" = true ]; then
        PRERELEASE_ARGS=(--prerelease=allow)
    fi

    info "Installing ${PACKAGE}${EXTRAS_SUFFIX} from PyPI..."
    uv pip install "${PACKAGE}${EXTRAS_SUFFIX}" --python "$YANZHITI_VENV/bin/python" --quiet --index-url "$PYPI_MIRROR" --refresh-package yanzhiti ${PRERELEASE_ARGS[@]+"${PRERELEASE_ARGS[@]}"}
fi

# Verify the CLI entry point exists
[ -x "$YANZHITI_VENV/bin/yanzhiti" ] || die "Installation failed: yanzhiti CLI not found in venv"
info "YanZhiTi installed successfully"

# ── Step 3.5: Install ScreenPIPE (local-first screen/audio capture) ──────────
# Optional but recommended: ScreenPIPE powers the "screen memory" proactive
# feature. Install is best-effort — any failure is warned, never fatal.
install_screenpipe() {
    info "Checking for ScreenPIPE (powers screen memory)..."
    if command -v screenpipe &>/dev/null; then
        info "ScreenPIPE already installed: $(command -v screenpipe)"
        return 0
    fi
    case "$OS" in
        Darwin)
            if command -v brew &>/dev/null; then
                info "Installing ScreenPIPE via Homebrew (best-effort)..."
                if brew install screenpipe; then
                    info "ScreenPIPE installed successfully"
                else
                    warn "ScreenPIPE install failed — screen memory will be inactive until you install it manually:"
                    warn "  brew install screenpipe"
                fi
            else
                warn "Homebrew not found — skipping ScreenPIPE install."
                warn "Install it later with: brew install screenpipe"
            fi
            ;;
        Linux)
            warn "Automatic ScreenPIPE install on Linux is not supported by this installer."
            warn "Install it manually (see https://github.com/mediar-ai/screenpipe) to enable screen memory."
            ;;
    esac
}
install_screenpipe

# Check console availability (for PyPI installs, check the installed package)
if [ "$_CONSOLE_AVAILABLE" = 0 ]; then
    # Check if console assets were included in the installed package
    CONSOLE_CHECK="$("$YANZHITI_VENV/bin/python" -c "import importlib.resources, yanzhiti; p=importlib.resources.files('yanzhiti')/'console'/'index.html'; print('yes' if p.is_file() else 'no')" 2>/dev/null || echo 'no')"
    if [ "$CONSOLE_CHECK" = "yes" ]; then
        _CONSOLE_AVAILABLE=1
    fi
fi

# ── Step 4: Create wrapper script ────────────────────────────────────────────
mkdir -p "$YANZHITI_BIN"

cat > "$YANZHITI_BIN/yanzhiti" << 'WRAPPER'
#!/usr/bin/env bash
# YanZhiTi CLI wrapper — delegates to the uv-managed environment.
set -euo pipefail

YANZHITI_HOME="${YANZHITI_HOME:-$HOME/.yanzhiti}"
REAL_BIN="$YANZHITI_HOME/venv/bin/yanzhiti"

if [ ! -x "$REAL_BIN" ]; then
    echo "Error: YanZhiTi environment not found at $YANZHITI_HOME/venv" >&2
    echo "Please reinstall: curl -fsSL <install-url> | bash" >&2
    exit 1
fi

exec "$REAL_BIN" "$@"
WRAPPER

chmod +x "$YANZHITI_BIN/yanzhiti"
info "Wrapper created at $YANZHITI_BIN/yanzhiti"

# ── Step 5: Update PATH in shell profile ─────────────────────────────────────
PATH_ENTRY="export PATH=\"\$HOME/.yanzhiti/bin:\$PATH\""

add_to_profile() {
    local profile="$1"
    if [ -f "$profile" ] && grep -qF '.yanzhiti/bin' "$profile"; then
        return 0  # already present
    fi
    if [ -f "$profile" ] || [ "$2" = "create" ]; then
        printf '\n# YanZhiTi\n%s\n' "$PATH_ENTRY" >> "$profile"
        info "Updated $profile"
        return 0
    fi
    return 1
}

UPDATED_PROFILE=false

case "$OS" in
    Darwin)
        add_to_profile "$HOME/.zshrc" "create" && UPDATED_PROFILE=true
        # Also update bash profile if it exists
        add_to_profile "$HOME/.bash_profile" "no-create" || true
        ;;
    Linux)
        add_to_profile "$HOME/.bashrc" "create" && UPDATED_PROFILE=true
        # Also update zshrc if it exists
        add_to_profile "$HOME/.zshrc" "no-create" || true
        ;;
esac

# ── Done ──────────────────────────────────────────────────────────────────────
echo ""
printf "${GREEN}${BOLD}YanZhiTi installed successfully!${RESET}\n"
echo ""

# Install summary
printf "  Install location:  ${BOLD}%s${RESET}\n" "$YANZHITI_HOME"
printf "  Python:            ${BOLD}%s${RESET}\n" "$("$YANZHITI_VENV/bin/python" --version 2>&1)"
if [ "$_CONSOLE_AVAILABLE" = 1 ]; then
    printf "  Console (web UI):  ${GREEN}available${RESET}\n"
else
    printf "  Console (web UI):  ${YELLOW}not available${RESET}\n"
    echo "                     Install Node.js and re-run to enable the web UI."
fi
echo ""

if [ "$UPDATED_PROFILE" = true ]; then
    echo "To get started, open a new terminal or run:"
    echo ""
    printf "  ${BOLD}source ~/.zshrc${RESET}  # or ~/.bashrc\n"
    echo ""
fi

echo "Then run:"
echo ""
printf "  ${BOLD}yanzhiti init${RESET}       # first-time setup\n"
printf "  ${BOLD}yanzhiti app${RESET}        # start YanZhiTi\n"
echo ""
printf "To upgrade later, re-run this installer.\n"
printf "To uninstall, run: ${BOLD}yanzhiti uninstall${RESET}\n"
