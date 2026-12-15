# Argo 一键安装脚本（Windows PowerShell 版）
# 与 install.sh 对齐：克隆/更新真源 + 依赖 + 可选 Skill 链接
# 用法：
#   powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1
#   powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1 --link C:\path\to\skill
#   $env:ARGO_HOME = "C:\path\to\argo"; powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1
#
# 安全提示：
#   - 本脚本经 git clone 落地（非网络下载），RemoteSigned 已足够放行本地脚本。
#     若因下载文件的 MOTW 被拦，先 `Unblock-File scripts\install.ps1` 再运行，
#     避免使用 `-ExecutionPolicy Bypass`（微软安全基线明确反对完全绕过执行策略）。
#   - 供应链加固：设 ARGO_PIN=<commit SHA> 使克隆后校验 HEAD 一致（与 install.sh 对齐）。
#
# 环境变量：
#   ARGO_HOME         安装目录，默认 $env:USERPROFILE\.local\share\argo
#   ARGO_REPO         仓库地址，默认 https://github.com/taxueseek/argo.git
#   ARGO_BRANCH       分支，默认 main
#   ARGO_SKIP_PIP     设为 1 则跳过 pip 安装
#   ARGO_LINK_TARGETS 分号分隔的 Skill 入口路径（可选）

$ErrorActionPreference = "Stop"

$Repo = if ($env:ARGO_REPO) { $env:ARGO_REPO } else { "https://github.com/taxueseek/argo.git" }
$Branch = if ($env:ARGO_BRANCH) { $env:ARGO_BRANCH } else { "main" }
$InstallDir = if ($env:ARGO_HOME) { $env:ARGO_HOME } else { Join-Path $env:USERPROFILE ".local\share\argo" }
$SkipPip = ($env:ARGO_SKIP_PIP -eq "1")
$Pin = if ($env:ARGO_PIN) { $env:ARGO_PIN } else { "" }
$LinkTargets = @()
# 逐个参数解析：--link <path> / --to <path> 收集其值，其他未知参数跳过
for ($i = 0; $i -lt $args.Count; $i++) {
    $a = $args[$i]
    if ($a -eq "--link" -or $a -eq "--to") {
        if ($i + 1 -lt $args.Count) { $LinkTargets += $args[$i + 1]; $i++ }
        continue
    }
    # 裸路径参数（未带开关）视为链接目标
    $LinkTargets += $a
}
if ($env:ARGO_LINK_TARGETS) {
    $LinkTargets += ($env:ARGO_LINK_TARGETS -split ";")
}

Write-Host "==> Argo 安装目录: $InstallDir"

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Error "需要 git，请先安装后再试。"
    exit 1
}
# 版本下限与 bin/argo 的 MIN_PYTHON、install.sh 保持一致：改一处就要改另外两处。
# Windows Store 的 python 假桩（%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe）
# 只会弹商店并以 9009 退出，Get-Command 找得到它却跑不了——必须真探活：
# 先 py 启动器（不吃假桩），再 python / python3，任一返回 1 即用它。
$script:py = $null
$script:pyExe = $null
foreach ($cand in @(@("py", "-3"), @("python"), @("python3"))) {
    if (-not (Get-Command $cand[0] -ErrorAction SilentlyContinue)) { continue }
    $candOk = (& $cand[0] @($cand[1..($cand.Count - 1)]) -c "import sys; print(1 if sys.version_info >= (3, 9) else 0)" 2>$null | Select-Object -First 1)
    if ($candOk -eq "1") {
        $script:py = $cand
        $script:pyExe = (Get-Command $cand[0] -ErrorAction SilentlyContinue).Source
        break
    }
}
if (-not $script:py) {
    Write-Error "需要 Python 3.9+（python 或 py 启动器）。若 PATH 只有 Windows Store 假桩，请从 python.org 安装并勾选加入 PATH 后重试。"
    exit 1
}

if (Test-Path (Join-Path $InstallDir ".git")) {
    Write-Host "==> 已有仓库，拉取更新 ($Branch)…"
    git -C $InstallDir fetch --depth 1 origin $Branch
    git -C $InstallDir checkout $Branch
    git -C $InstallDir pull --ff-only origin $Branch
    if ($LASTEXITCODE -ne 0) { Write-Host "[warn] pull --ff-only 失败，跳过" }
} elseif ((Test-Path $InstallDir) -and (Test-Path (Join-Path $InstallDir "scripts\search.py"))) {
    Write-Host "==> 目录已存在且含 Argo 源码，跳过克隆: $InstallDir"
} else {
    Write-Host "==> 克隆仓库…"
    New-Item -ItemType Directory -Force -Path (Split-Path $InstallDir) | Out-Null
    git clone --depth 1 --branch $Branch $Repo $InstallDir
    if ($LASTEXITCODE -ne 0 -and $Repo -like "*github.com*") {
        $MirrorRepo = "https://ghfast.top/" + $Repo
        Write-Host "[warn] 直连 GitHub 失败，尝试加速镜像: $MirrorRepo …"
        git clone --depth 1 --branch $Branch $MirrorRepo $InstallDir
        if ($LASTEXITCODE -ne 0) {
            Write-Error "克隆失败。若处于受限网络环境，可尝试手动克隆或设置 ARGO_REPO 环境变量。"
            exit 1
        }
    }
}

# 供应链加固：固定 commit 校验（ARGO_PIN），与 install.sh 对齐
if ($Pin) {
    $actualHead = if (Test-Path (Join-Path $InstallDir ".git")) {
        (git -C $InstallDir rev-parse HEAD 2>$null)
    } else { "unknown" }
    if ($actualHead.Trim() -ne $Pin) {
        Write-Error "供应链校验失败：固定 commit 为 ${Pin}，实际 HEAD 为 ${actualHead}。请人工核查仓库来源。"
        exit 1
    }
    Write-Host "==> 供应链校验通过: HEAD=$Pin"
}

if (-not $SkipPip) {
    # 与 install.sh 同一策略：依赖优先装进 $InstallDir\.venv（bin/argo 的
    # 解释器候选链会自动发现它，见 _venv_python）。Windows 的 python.org
    # 安装包通常不受 PEP 668 限制，但 venv 仍优于全局安装：不污染全局
    # site-packages，卸载/升级干净，与 macOS/Linux 行为一致。
    #
    # 2026-11-09 收口：有 uv 时走 `uv sync --frozen --group dev`——解释器版本读
    # 仓内 .python-version、依赖版本读 uv.lock，装出来的环境与 CI 完全一致。
    # 显式传 --python 而不是只靠 .python-version：与 install.sh 同因，环境变量
    # UV_PYTHON 会覆盖 .python-version（实测会把 3.14 的 venv 换成 3.15）。
    $VenvDir = Join-Path $InstallDir ".venv"
    $VenvPy = Join-Path $VenvDir "Scripts\python.exe"
    $script:venvReady = $false
    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($uvCmd) {
        $pinnedPy = if (Test-Path (Join-Path $InstallDir ".python-version")) {
            (Get-Content (Join-Path $InstallDir ".python-version") -Raw).Trim()
        } else { "3.12" }
        Write-Host "==> 用 uv 按 .python-version（${pinnedPy}）+ uv.lock 同步环境…"
        & $uvCmd.Source venv $VenvDir --python $pinnedPy 2>$null
        & $uvCmd.Source sync --frozen --group dev --python $pinnedPy 2>$null
        if ($LASTEXITCODE -eq 0 -and (Test-Path $VenvPy)) {
            $script:venvReady = $true
            Write-Host "==> 依赖就绪（解释器: ${VenvPy}）"
        } else {
            Write-Host "[warn] uv sync 失败，回退 python -m venv + pip…"
            Remove-Item -Recurse -Force $VenvDir -ErrorAction SilentlyContinue
        }
    }
    if (-not $script:venvReady) {
        if (-not (Test-Path $VenvPy)) { & $script:py -m venv $VenvDir 2>$null }
        if ($LASTEXITCODE -eq 0 -and (Test-Path $VenvPy)) {
            $script:venvReady = $true
            Write-Host "==> 创建虚拟环境: ${VenvDir}（依赖装在这里，不碰系统 Python）"
        }
    }
    if (-not $script:venvReady) {
        Write-Host "[warn] venv 不可用，回退系统 pip 安装…"
        Write-Host "==> 安装依赖 (PyYAML)…"
        & $script:py -m pip install pyyaml
        if ($LASTEXITCODE -ne 0) {
            & $script:py -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple pyyaml
        }
        if ($LASTEXITCODE -ne 0) { Write-Host "[warn] pip 安装 PyYAML 失败，可手动: pip install pyyaml" }
        Write-Host "==> 安装可选增强 (curl_cffi: TLS 指纹伪造；rapidfuzz: 去重模糊近重复复核；selectolax: HTML SERP 极速解析；缺失不影响核心功能)…"
        & $script:py -m pip install curl_cffi
        if ($LASTEXITCODE -ne 0) {
            & $script:py -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple curl_cffi
        }
        if ($LASTEXITCODE -ne 0) { Write-Host "[warn] pip 安装 curl_cffi 失败（可选依赖）" }
        & $script:py -m pip install rapidfuzz
        if ($LASTEXITCODE -ne 0) {
            & $script:py -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple rapidfuzz
        }
        if ($LASTEXITCODE -ne 0) { Write-Host "[warn] pip 安装 rapidfuzz 失败（可选依赖，缺失时去重回退纯 minhash）" }
        & $script:py -m pip install selectolax
        if ($LASTEXITCODE -ne 0) {
            & $script:py -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple selectolax
        }
        if ($LASTEXITCODE -ne 0) { Write-Host "[warn] pip 安装 selectolax 失败（可选依赖，缺失时 HTML 解析回退 BeautifulSoup）" }
    }
}

if ($LinkTargets.Count -gt 0 -or (Test-Path (Join-Path $InstallDir "installs.local.yaml"))) {
    Write-Host "==> 链接 Skill 入口（符号链接回真源，不复制）…"
    $linkArgs = @()
    foreach ($t in $LinkTargets) { if ($t) { $linkArgs += @("--to", $t) } }
    & $script:py (Join-Path $InstallDir "scripts\link_source.py") @linkArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[warn] 链接未完成。可稍后手动:"
        Write-Host "  python $InstallDir\scripts\link_source.py --to C:\Users\you\.claude\skills\argo"
    }
}

Write-Host ""
Write-Host "==> 安装完成"
Write-Host ""
$pyLabel = $script:py -join " "
# 文档里的解释器：venv 在就用它（与 bin/argo 的选择一致，避免「装好了但
# 示例跑不起来」——回退安装时系统 python 可能没有 PyYAML）。
$VenvDocPy = Join-Path $InstallDir ".venv\Scripts\python.exe"
if (Test-Path $VenvDocPy) { $pyLabel = "& `"$VenvDocPy`"" }
Write-Host "快速验证:"
Write-Host "  $pyLabel $InstallDir\scripts\search.py ""Python asyncio"" --json"
Write-Host "  $pyLabel $InstallDir\scripts\search.py --list-engines"
Write-Host ""
Write-Host "启动 MCP（给 Claude / Kimi / Cursor 等用）:"
Write-Host "  & $pyLabel $InstallDir\scripts\mcp_server.py"
Write-Host ""
Write-Host "或用 npx（需 Node.js 18+，推荐，不依赖 npm 发版）:"
Write-Host "  npx -y github:taxueseek/argo"
Write-Host ""
Write-Host "客户端 MCP 配置示例（command 用解释器绝对路径：GUI 宿主的子进程 PATH 常缺 python）:"
$pythonExe = $null
if (Test-Path $VenvDocPy) { $pythonExe = $VenvDocPy }
if (-not $pythonExe) { $pythonExe = $script:pyExe }
if (-not $pythonExe) { $pythonExe = $script:py[0] }
Write-Host @"
{
  "mcpServers": {
    "argo": {
      "command": "$pythonExe",
      "args": ["$InstallDir\scripts\mcp_server.py"]
    }
  }
}
"@
Write-Host ""
Write-Host "可选：把 Skill 挂到本机 Agent 目录（不复制代码）:"
Write-Host "  python $InstallDir\scripts\link_source.py --to $env:USERPROFILE\.claude\skills\argo"
Write-Host "  python $InstallDir\scripts\link_source.py --to $env:USERPROFILE\.agents\skills\argo"
Write-Host ""
Write-Host "文档: https://github.com/taxueseek/argo"
