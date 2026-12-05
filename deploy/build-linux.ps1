param([ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')][string]$Version='v0.2.0-rc1')
$ErrorActionPreference='Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Push-Location $root
try {
 $dest=Join-Path $root ('.release\'+$Version)
 if(Test-Path -LiteralPath $dest){throw 'Choose a new release version; existing builds are not overwritten'}
 $go=Join-Path $root '.tools\go\bin\go.exe'
 if(!(Test-Path -LiteralPath $go)){$go=(Get-Command go.exe).Source}
 $env:GOCACHE=Join-Path $root '.gocache'
 & npm.cmd run build
 if($LASTEXITCODE){throw 'Frontend build failed'}
 & $go test ./cmd/water-distance
 if($LASTEXITCODE){throw 'Gateway tests failed'}
 $app=Join-Path $dest 'app'
 New-Item -ItemType Directory -Force (Join-Path $app 'bin'),(Join-Path $app 'web'),(Join-Path $app 'experiments\whole-basin'),(Join-Path $app 'deploy')|Out-Null
 $env:GOOS='linux';$env:GOARCH='amd64';$env:CGO_ENABLED='0'
 & $go build -trimpath -o (Join-Path $app 'bin\water-distance') ./cmd/water-distance
 if($LASTEXITCODE){throw 'Linux gateway build failed'}
 & $go build -trimpath -o (Join-Path $app 'bin\fastsearch') ./experiments/whole-basin/fastsearch
 if($LASTEXITCODE){throw 'Linux search build failed'}
 Copy-Item -LiteralPath (Join-Path $root 'web\dist') -Destination (Join-Path $app 'web') -Recurse
 foreach($n in ('atlas_http.py','share_store.py','stats_dashboard.py','atlas_route.py','visibility.py','audit_offline.py','audit_barrier_edges.py','cases.py','mesh.py')){
  Copy-Item -LiteralPath (Join-Path $root "experiments\whole-basin\$n") -Destination (Join-Path $app 'experiments\whole-basin')
 }
 foreach($n in ('requirements.txt','data_manifest.py','water-distance-router.service','water-distance-web.service','water-distance-share-backup.service','water-distance-share-backup.timer','water-distance-stats.service','Caddyfile.example','README.md')){
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot $n) -Destination (Join-Path $app 'deploy')
 }
 $archive=Join-Path $dest "water-distance-$Version-linux-amd64.tar.gz"
 & python.exe -B (Join-Path $PSScriptRoot 'data_manifest.py') pack-app $app $archive
 if($LASTEXITCODE){throw 'Release archive creation failed'}
 & python.exe -B (Join-Path $PSScriptRoot 'data_manifest.py') pack (Join-Path $root '.tools\whole-basin') (Join-Path $dest 'data')
 if($LASTEXITCODE){throw 'Data package creation failed'}
 Get-ChildItem $dest -File -Recurse | Where-Object {$_.Name -match '\.tar\.gz$'}|Select-Object Name,Length
} finally {Pop-Location}
