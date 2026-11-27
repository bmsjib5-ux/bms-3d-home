# -*- coding: utf-8 -*-
"""Build ONE file that installs BMS 3D Home on another Windows PC:  setup/BMS-3D-Home-Setup-<date>.cmd

    python setup/make-installer.py

The .cmd is a short batch header + a PowerShell installer + the whole app as a base64 zip.
Double-click it on the target PC: it asks for the folder (default C:\\BMS-3D-Home), copies the
files, keeps the PORT of an existing install, makes a desktop shortcut, can add a Windows-startup
shortcut and the LAN/firewall rule, then starts start.bat. Needs only Windows PowerShell 5.1
(built into Windows 10/11); Python is optional on the target (start.bat falls back to serve.ps1).

Contents = files tracked by git + new files not ignored by .gitignore (same set GitHub gets),
without setup/ and dot-files, so ignored local files (internal IPs, deploy scripts) never go in.
Everything in the .cmd is ASCII: Thai text breaks cmd.exe and PowerShell 5.1 reads a file
without BOM as the ANSI code page.
"""
import base64, io, os, subprocess, sys, time, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, 'setup')


def git(*a):
    return subprocess.run(['git', '-C', ROOT, *a], capture_output=True, check=True).stdout.decode('utf-8')


def file_list():
    names = set(git('ls-files', '-z').split('\0')) | set(git('ls-files', '-z', '--others', '--exclude-standard').split('\0'))
    out = []
    for p in sorted(n for n in names if n):
        if p.startswith('setup/') or os.path.basename(p).startswith('.'):
            continue
        if os.path.isfile(os.path.join(ROOT, *p.split('/'))):
            out.append(p)
    return out


BAT = r'''@echo off
REM ==============================================================
REM  BMS 3D Home - single-file installer
REM  Built {built} from commit {commit} ({count} files)
REM
REM  Double-click to install on this PC. It asks where to install
REM  (default C:\BMS-3D-Home), keeps the PORT of an old install,
REM  makes a desktop shortcut and starts the apps.
REM
REM  Options (for IT / remote install):
REM    /dir D:\BMS-3D-Home   install folder
REM    /quiet                no questions (use defaults + options)
REM    /autostart            start with Windows (Startup shortcut)
REM    /lan                  allow other PCs (firewall, needs admin)
REM    /no-start             do not start the apps at the end
REM    /no-shortcut          no desktop shortcut
REM
REM  Needs only Windows PowerShell (Windows 10/11). Nothing is sent
REM  anywhere - the files are inside this .cmd.
REM  ASCII only on purpose - Thai text breaks cmd.exe parsing.
REM ==============================================================
setlocal
set "BMS3D_SELF=%~f0"
set BMS3D_ARGS=%*
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:BMS3D_SELF); $a=$s.LastIndexOf('#'+'PS-BEGIN'); $b=$s.LastIndexOf('#'+'PS-END'); Invoke-Expression $s.Substring($a,$b-$a)"
exit /b %ERRORLEVEL%
'''

PS = r'''#PS-BEGIN
$ErrorActionPreference = 'Stop'
$BUILT = '{built}'; $COMMIT = '{commit}'; $COUNT = {count}
$opt = @{{ dir = ''; quiet = $false; autostart = $false; lan = $false; nostart = $false; noshortcut = $false }}
$tok = @([regex]::Matches([string]$env:BMS3D_ARGS, '"[^"]*"|\S+') | ForEach-Object {{ $_.Value.Trim('"') }})
for ($i = 0; $i -lt $tok.Count; $i++) {{
  switch -regex ($tok[$i]) {{
    '^[/-]dir$'       {{ if ($i + 1 -lt $tok.Count) {{ $i++; $opt.dir = $tok[$i] }} }}
    '^[/-]quiet$'     {{ $opt.quiet = $true }}
    '^[/-]autostart$' {{ $opt.autostart = $true }}
    '^[/-]lan$'       {{ $opt.lan = $true }}
    '^[/-]no-start$'  {{ $opt.nostart = $true }}
    '^[/-]no-shortcut$' {{ $opt.noshortcut = $true }}
  }}
}}
function Say($t, $c = 'Gray') {{ Write-Host $t -ForegroundColor $c }}
function Ask($q, $def) {{
  if ($opt.quiet) {{ return $def }}
  $d = if ($def) {{ 'Y/n' }} else {{ 'y/N' }}
  $a = Read-Host "$q [$d]"
  if ([string]::IsNullOrWhiteSpace($a)) {{ return $def }}
  return $a.Trim() -match '^(y|yes)$'
}}
function Done($code) {{ if (-not $opt.quiet) {{ Read-Host 'Press Enter to close' | Out-Null }}; exit $code }}
$tmp = $null
try {{
  Say '=============================================================='
  Say "  BMS 3D Home - installer (built $BUILT, commit $COMMIT, $COUNT files)" 'Cyan'
  Say '=============================================================='
  Say ''

  # ---- install folder: option > question > C:\BMS-3D-Home (fallback: user profile when C:\ is not writable)
  $dest = $opt.dir
  if (-not $dest) {{
    $dest = 'C:\BMS-3D-Home'
    if (-not $opt.quiet) {{ $a = Read-Host "Install folder [Enter = $dest]"; if (-not [string]::IsNullOrWhiteSpace($a)) {{ $dest = $a.Trim().Trim('"') }} }}
  }}
  $dest = [IO.Path]::GetFullPath($dest)
  try {{ New-Item -ItemType Directory -Force -Path $dest | Out-Null; $probe = Join-Path $dest ('.w' + [guid]::NewGuid().ToString('N')); [IO.File]::WriteAllText($probe, 'x'); Remove-Item $probe -Force }}
  catch {{
    if ($opt.dir) {{ throw "Cannot write to $dest - choose another folder or run as administrator." }}
    $dest = Join-Path $env:USERPROFILE 'BMS-3D-Home'
    Say "  C:\ is not writable for this user - installing to $dest instead" 'Yellow'
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
  }}

  # ---- keep the PORT of an old install (start.bat: set PORT=....)
  $oldStart = Join-Path $dest 'start.bat'; $port = $null
  if (Test-Path $oldStart) {{
    $m = Select-String -Path $oldStart -Pattern '^\s*set\s+PORT=(\d+)' | Select-Object -First 1
    if ($m) {{ $port = $m.Matches[0].Groups[1].Value }}
    Say "  Updating the existing install in $dest" 'Yellow'
  }}

  # ---- unpack the payload (base64 zip after the #PAYLOAD line of this file)
  Say '  [1/4] Unpacking...'
  $s = [IO.File]::ReadAllText($env:BMS3D_SELF)
  $p = $s.LastIndexOf('#' + 'PAYLOAD')
  if ($p -lt 0) {{ throw 'The installer file is incomplete (no payload). Copy it again.' }}
  $bytes = [Convert]::FromBase64String($s.Substring($p + 8))
  $s = $null
  Add-Type -AssemblyName System.IO.Compression
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $ms = New-Object IO.MemoryStream(,$bytes); $bytes = $null
  $za = New-Object IO.Compression.ZipArchive($ms)

  # ---- write each file straight from the zip (overwrite app files, leave anything else in the folder alone)
  Say "  [2/4] Copying to $dest"
  $n = 0
  try {{
    foreach ($e in $za.Entries) {{
      if (-not $e.Name) {{ continue }}
      $rel = $e.FullName -replace '/', '\'
      if ($rel -match '(^|\\)\.\.(\\|$)' -or [IO.Path]::IsPathRooted($rel)) {{ throw "Bad path in payload: $rel" }}
      $to = Join-Path $dest $rel
      $dir = Split-Path $to -Parent
      if (-not (Test-Path -LiteralPath $dir)) {{ New-Item -ItemType Directory -Force -Path $dir | Out-Null }}
      [IO.Compression.ZipFileExtensions]::ExtractToFile($e, $to, $true)
      $n++
    }}
  }} finally {{ $za.Dispose(); $ms.Dispose() }}
  if ($port) {{
    $sb = Join-Path $dest 'start.bat'
    $txt = [IO.File]::ReadAllText($sb)
    $txt = [regex]::Replace($txt, '(?m)^(\s*set\s+PORT=)\d+', '${{1}}' + $port)
    [IO.File]::WriteAllText($sb, $txt, [Text.Encoding]::ASCII)
    Say "        kept PORT=$port from the old start.bat"
  }}
  $m = Select-String -Path (Join-Path $dest 'start.bat') -Pattern '^\s*set\s+PORT=(\d+)' | Select-Object -First 1
  $port = if ($m) {{ $m.Matches[0].Groups[1].Value }} else {{ '8805' }}
  [IO.File]::WriteAllText((Join-Path $dest 'VERSION.txt'), "BMS 3D Home`r`nbuilt $BUILT`r`ncommit $COMMIT`r`ninstalled $(Get-Date -Format 'yyyy-MM-dd HH:mm')`r`n", [Text.Encoding]::ASCII)
  Say "        $n files" 'Green'

  # ---- shortcuts
  Say '  [3/4] Shortcuts'
  $sh = New-Object -ComObject WScript.Shell
  function Link($path, $args2) {{
    $l = $sh.CreateShortcut($path)
    $l.TargetPath = Join-Path $dest 'start.bat'; $l.Arguments = $args2
    $l.WorkingDirectory = $dest; $l.WindowStyle = 7; $l.Description = 'BMS 3D Home'
    $l.Save()
  }}
  if (-not $opt.noshortcut) {{ Link (Join-Path ([Environment]::GetFolderPath('Desktop')) 'BMS 3D Home.lnk') ''; Say '        desktop: BMS 3D Home' 'Green' }}
  $startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'BMS 3D Home.lnk'
  $auto = $opt.autostart -or (Test-Path $startup)
  if (-not $opt.autostart -and -not $opt.quiet) {{ $auto = Ask '        Start BMS 3D Home when Windows starts (display PC)?' $auto }}
  if ($auto) {{ Link $startup ''; Say '        Windows startup: on' 'Green' }}
  elseif (Test-Path $startup) {{ Remove-Item $startup -Force; Say '        Windows startup: off' }}

  # ---- LAN access (firewall + URL reservation, Enable-LAN.bat asks for admin itself)
  $lan = $opt.lan
  if (-not $lan -and -not $opt.quiet) {{ $lan = Ask "        Let other PCs open it from this PC (port $port, needs admin)?" $false }}
  if ($lan) {{ Start-Process -FilePath (Join-Path $dest 'Enable-LAN.bat') -WorkingDirectory $dest -Wait }}

  Say ''
  Say '  [4/4] Done' 'Green'
  Say "        Folder : $dest"
  Say "        Open   : http://localhost:$port/index.html  (double-click 'BMS 3D Home' on the desktop)"
  Say '        Each app asks for the BMS Session ID of your hospital the first time.'
  Say ''
  $go = -not $opt.nostart
  if ($go -and -not $opt.quiet) {{ $go = Ask '  Start BMS 3D Home now?' $true }}
  if ($go) {{ Start-Process -FilePath (Join-Path $dest 'start.bat') -WorkingDirectory $dest }}
  if (-not $opt.quiet) {{ Read-Host 'Press Enter to close' | Out-Null }}
  exit 0
}}
catch {{
  Say ''
  Say ('  [ERROR] ' + $_.Exception.Message) 'Red'
  Done 1
}}
finally {{
  if ($tmp -and (Test-Path $tmp)) {{ Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }}
}}
#PS-END
'''


def main():
    files = file_list()
    commit = git('rev-parse', '--short', 'HEAD').strip()
    if git('status', '--porcelain').strip():
        commit += '+changes'
    built = time.strftime('%Y-%m-%d %H:%M')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in files:
            z.write(os.path.join(ROOT, *p.split('/')), p)
    data = buf.getvalue()
    b64 = base64.b64encode(data).decode('ascii')
    lines = '\r\n'.join(b64[i:i + 120] for i in range(0, len(b64), 120))
    fmt = dict(built=built, commit=commit, count=len(files))
    text = BAT.format(**fmt) + PS.format(**fmt) + '#PAYLOAD\r\n' + lines + '\r\n'
    text = text.replace('\r\n', '\n').replace('\n', '\r\n')
    text.encode('ascii')                                  # fail loudly if anything non-ASCII slipped in
    name = 'BMS-3D-Home-Setup-%s.cmd' % time.strftime('%Y%m%d')
    out = os.path.join(OUT_DIR, name)
    with open(out, 'w', encoding='ascii', newline='') as fh:
        fh.write(text)
    print('wrote %s  (%d files, zip %.1f MB, installer %.1f MB)' % (out, len(files), len(data) / 1048576, len(text) / 1048576))


if __name__ == '__main__':
    main()
