# Copy assistant-stocks into Ubuntu (which cannot read Windows drives) and install it there. Safe to re-run.
#   powershell -ExecutionPolicy Bypass -File modules\stocks\install.ps1 [-TestsOnly]
param([switch]$TestsOnly)
$ErrorActionPreference = 'Stop'
$distro = 'Ubuntu-24.04'
$user = (wsl.exe -d $distro -e whoami).Trim()
$dest = "\\wsl.localhost\$distro\home\$user\.assistant\stocks\app"
New-Item -ItemType Directory -Force $dest | Out-Null
$files = 'ta.py', 'news.py', 'review.py', 'run.py', 'memory.py', 'drivers.py', 'outlook.py', 'test_outlook.py', 'onepct.py', 'test_onepct.py', 'learn.py', 'test_learn.py', 'live.py', 'test_live.py', 'tone.py', 'test_tone.py', 'test_memory.py', 'test_drivers.py', 'pyproject.toml', 'watchlist.example.yaml', 'install.sh',
         'test_ta.py', 'test_news.py', 'test_run.py', 'kronos_fc.py', 'test_kronos_fc.py', 'runwatch.py', 'test_runwatch.py', 'universe.py', 'fundcheck.py', 'test_fundcheck.py', 'sellplan.py', 'test_sellplan.py', 'timeframes.py', 'test_timeframes.py', 'filings.py', 'test_filings.py', 'research.py', 'test_research.py',
         'kronos_model\__init__.py', 'kronos_model\kronos.py', 'kronos_model\module.py', 'kronos_model\LICENSE'
New-Item -ItemType Directory -Force (Join-Path $dest 'kronos_model') | Out-Null
foreach ($f in $files) {
    # Linux line endings, so bash and Python read them cleanly
    $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot $f)) -replace "`r`n", "`n"
    [IO.File]::WriteAllText((Join-Path $dest $f), $text, (New-Object Text.UTF8Encoding $false))
}
# The Hermes tool stock_outlook (enable it once: plugin assistant-stocks, toolset stocks; see README)
$plugin = "\\wsl.localhost\$distro\home\$user\.hermes\plugins\assistant-stocks"
New-Item -ItemType Directory -Force $plugin | Out-Null
foreach ($f in 'plugin.yaml', '__init__.py') {
    $text = [IO.File]::ReadAllText((Join-Path $PSScriptRoot "hermes-plugin\$f")) -replace "`r`n", "`n"
    [IO.File]::WriteAllText((Join-Path $plugin $f), $text, (New-Object Text.UTF8Encoding $false))
}
if ($TestsOnly) {
    wsl.exe -d $distro -e bash -lc 'cd ~/.assistant/stocks/app && ~/.local/bin/uv sync --quiet && .venv/bin/python -m pytest -q'
} else {
    wsl.exe -d $distro -e bash -lc 'bash ~/.assistant/stocks/app/install.sh'
}
