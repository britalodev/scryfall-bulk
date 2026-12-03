<#
.SYNOPSIS
    Empacota o codigo e faz o deploy do scryfall-bulk no cluster k3s.

.DESCRIPTION
    O cluster nao tem registry de imagens, entao o codigo vai num Secret como
    tarball base64 (ConfigMap nao aceita chaves com "/") e as dependencias sao
    instaladas por um initContainer.

.EXAMPLE
    .\scripts\deploy.ps1
    .\scripts\deploy.ps1 -Token "meu-token"
    .\scripts\deploy.ps1 -SkipTokenRotation
#>
[CmdletBinding()]
param(
    [string]$Token = "",
    [string]$Namespace = "scryfall",
    [switch]$SkipTokenRotation
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command kubectl -ErrorAction SilentlyContinue)) {
    throw "kubectl nao encontrado no PATH"
}

Write-Host "==> empacotando o codigo" -ForegroundColor Cyan
$tmp = Join-Path $root "scryfall-bulk-src.tar.gz"
if (Test-Path $tmp) { Remove-Item $tmp -Force }
tar -czf $tmp -C src scryfall_bulk
if ($LASTEXITCODE -ne 0) { throw "falha ao empacotar" }
$b64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes($tmp))
Set-Content -Path "$tmp.b64" -Value $b64 -NoNewline
Write-Host "    $([IO.FileInfo]$tmp).Length bytes -> $($b64.Length) chars base64"

Write-Host "==> namespace" -ForegroundColor Cyan
kubectl apply -f k8s/namespace.yaml | Out-Null

Write-Host "==> secret com o codigo" -ForegroundColor Cyan
kubectl -n $Namespace delete secret scryfall-bulk-src --ignore-not-found | Out-Null
kubectl -n $Namespace create secret generic scryfall-bulk-src `
    --from-file=src.b64="$tmp.b64" --dry-run=client -o yaml | kubectl apply -f -

Write-Host "==> secret com o token" -ForegroundColor Cyan
if (-not $SkipTokenRotation) {
    # Rotaciona: token novo a cada deploy. O token NAO e gravado em disco no
    # projeto (evita vazar junto se a pasta for compartilhada); a fonte de
    # verdade e o Secret do cluster.
    if (-not $Token) { $Token = -join ((1..48) | ForEach-Object { '{0:x}' -f (Get-Random -Max 16) }) }
    Write-Host "    token novo gerado (rotacao). Use -Token para fixar um valor." -ForegroundColor DarkGray
}

if (-not $Token) {
    if ($SkipTokenRotation) {
        # Mantem o token atual: le do Secret ja existente no cluster.
        $Token = (kubectl -n $Namespace get secret scryfall-bulk -o jsonpath='{.data.token}' 2>$null)
        if ($Token) { $Token = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Token)) }
        if (-not $Token) { throw "token nao encontrado: nada em -Token, secret scryfall-bulk ausente, e -SkipTokenRotation foi pedido" }
    }
    else {
        $TokenFile = Join-Path $root ".mcp-token"
        if (Test-Path $TokenFile) { $Token = (Get-Content $TokenFile -Raw).Trim() }
        else { throw "token nao definido" }
    }
}
kubectl -n $Namespace delete secret scryfall-bulk --ignore-not-found | Out-Null
kubectl -n $Namespace create secret generic scryfall-bulk `
    --from-literal=token=$Token --dry-run=client -o yaml | kubectl apply -f -

# O manifest usa `mcp-scryfall.britalodev.com` como host do Ingress e o mesmo
# host na allowlist. Se o cluster JA tem um host/allowlist reais, guardo e
# reaplico depois do apply para nao derrubar a instalacao existente.
$hostAtual = ""
try { $hostAtual = (kubectl -n $Namespace get ingress scryfall-bulk -o jsonpath='{.spec.rules[0].host}' 2>$null) } catch { }
$allowedAtual = ""
try {
    $dep = kubectl -n $Namespace get deploy scryfall-bulk -o json 2>$null | ConvertFrom-Json
    $allowedAtual = ($dep.spec.template.spec.containers[0].env | Where-Object { $_.name -eq "MCP_ALLOWED_HOSTS" }).value
} catch { }

Write-Host "==> mcp" -ForegroundColor Cyan
kubectl apply -f k8s/mcp.yaml

if ($hostAtual -and $hostAtual -notlike "*britalodev.com*") {
    Write-Host "    preservando host do Ingress: $hostAtual" -ForegroundColor DarkGray
    $ingPatch = Join-Path $env:TEMP "scryfall-ingress-host.json"
    Set-Content -Path $ingPatch -Value ('[{"op":"replace","path":"/spec/rules/0/host","value":"' + $hostAtual + '"}]') -NoNewline
    kubectl -n $Namespace patch ingress scryfall-bulk --type=json --patch-file $ingPatch | Out-Null
}
if ($allowedAtual -and $allowedAtual -notlike "*britalodev.com*") {
    Write-Host "    preservando MCP_ALLOWED_HOSTS do cluster" -ForegroundColor DarkGray
    kubectl -n $Namespace set env deploy/scryfall-bulk "MCP_ALLOWED_HOSTS=$allowedAtual" | Out-Null
}

Write-Host "==> cronjob de sync" -ForegroundColor Cyan
kubectl apply -f k8s/sync-cronjob.yaml

# O codigo esta num Secret: mudar o Secret NAO reinicia o pod. O checksum no
# template forca o rollout quando o codigo muda.
$hash = (Get-FileHash $tmp -Algorithm SHA256).Hash.Substring(0, 16).ToLower()
Write-Host "==> forcando rollout (checksum $hash)" -ForegroundColor Cyan
# Via arquivo: o kubectl.exe do Windows embaralha as aspas de um -p inline.
$patchFile = Join-Path $env:TEMP "scryfall-checksum.json"
$patch = '[{"op":"replace","path":"/spec/template/metadata/annotations/checksum~1source","value":"' + $hash + '"}]'
Set-Content -Path $patchFile -Value $patch -NoNewline
kubectl -n $Namespace patch deploy scryfall-bulk --type=json --patch-file $patchFile | Out-Null

Write-Host "==> aguardando rollout" -ForegroundColor Cyan
# O primeiro start baixa ~500 MB de bulk files e indexa: pode levar alguns
# minutos. O timeout é generoso de propósito.
kubectl -n $Namespace rollout status deploy/scryfall-bulk --timeout=900s

Write-Host "==> estado" -ForegroundColor Cyan
kubectl -n $Namespace get pods,svc,ingress,cronjob

Write-Host ""
Write-Host "pronto. o token fica no Secret 'scryfall-bulk' (nao e gravado no projeto)." -ForegroundColor Green
Write-Host "para ler o token atual:"
Write-Host "  kubectl -n $Namespace get secret scryfall-bulk -o jsonpath='{.data.token}' | % { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(`$_)) }"
Write-Host "registrar no opencode:"
Write-Host "  python scripts/register_opencode.py --url http://mcp-scryfall.britalodev.com/mcp --token SEU_TOKEN"
