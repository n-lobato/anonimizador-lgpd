param(
    [Parameter(Mandatory = $true)][string]$InstaladorNovo,
    [Parameter(Mandatory = $true)][string]$VersaoEsperada
)
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_OS -ne 'Windows' -or $env:GITHUB_ACTIONS -ne 'true') {
    throw 'Este teste instala o programa e deve rodar apenas no Windows descartável do GitHub Actions.'
}
$pasta = Join-Path $env:LOCALAPPDATA 'Programs\Anonimizador LGPD'
$config = Join-Path $env:APPDATA 'AnonimizadorLGPD'
if ((Test-Path (Join-Path $pasta 'AnonimizadorLGPD.exe')) -or (Test-Path $config)) {
    throw 'O ambiente de teste precisa estar sem instalação ou configurações anteriores.'
}
$chaveBase = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall'
$opcoes = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/CURRENTUSER', '/NORESTART')
function Instalar([string]$Arquivo, [string]$Versao) {
    $proc = Start-Process -Wait -PassThru -FilePath $Arquivo -ArgumentList $opcoes
    if ($proc.ExitCode -ne 0) { throw "O instalador $Versao retornou $($proc.ExitCode)." }
    $registros = @(Get-ChildItem $chaveBase | Where-Object {
        $_.GetValue('DisplayName') -eq 'Anonimizador LGPD'
    })
    if ($registros.Count -ne 1 -or $registros[0].GetValue('DisplayVersion') -ne $Versao) {
        throw "A versão $Versao não aparece como a única instalação registrada."
    }
    if (-not (Test-Path (Join-Path $pasta 'anonimizador-cli.exe') -PathType Leaf)) {
        throw "A linha de comando da versão $Versao não foi instalada."
    }
}
$tmp = Join-Path $env:RUNNER_TEMP ('upgrade-anonimizador-' + [guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $anterior = Join-Path $tmp 'instalador-1.4.2.exe'
    $url = 'https://github.com/n-lobato/anonimizador-lgpd/releases/download/v1.4.2/AnonimizadorLGPD-windows-instalador.exe'
    Invoke-WebRequest -Uri $url -OutFile $anterior -TimeoutSec 120
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $anterior).Hash
    if ($hash -ne '9bf4a4e5202d829578b4e0f52b18cdcc871b7218fefcdcacfafeb6d39a4bfc72') {
        throw 'SHA-256 do instalador histórico não corresponde à release oficial.'
    }
    Instalar $anterior '1.4.2'

    New-Item -ItemType Directory -Force -Path $config | Out-Null
    $configJson = Join-Path $config 'config.json'
    $termosJson = Join-Path $config 'termos.json'
    '{"ocr":false,"gerar_relatorio":false}' | Set-Content -LiteralPath $configJson -Encoding utf8NoBOM
    '{"sempre":[{"termo":"Projeto Horizonte","tipo":"TERMO"}],"nunca":[]}' |
        Set-Content -LiteralPath $termosJson -Encoding utf8NoBOM
    $configHash = (Get-FileHash -LiteralPath $configJson).Hash
    $termosHash = (Get-FileHash -LiteralPath $termosJson).Hash

    Instalar (Resolve-Path -LiteralPath $InstaladorNovo).Path $VersaoEsperada
    if ((Get-FileHash -LiteralPath $configJson).Hash -ne $configHash -or
        (Get-FileHash -LiteralPath $termosJson).Hash -ne $termosHash) {
        throw 'A atualização alterou configurações ou termos personalizados.'
    }

    $entrada = Join-Path $tmp 'amostra.txt'
    $saida = Join-Path $tmp 'saida'
    'Requerente: Pedro Henrique Alves, CPF 529.982.247-25. Projeto Horizonte.' |
        Set-Content -LiteralPath $entrada -Encoding utf8NoBOM
    & (Join-Path $pasta 'anonimizador-cli.exe') $entrada -o $saida
    if ($LASTEXITCODE -ne 0) { throw 'A linha de comando falhou depois da atualização.' }
    $texto = Get-Content -LiteralPath (Join-Path $saida 'amostra_anonimizado.txt') -Raw
    if ($texto -match '529\.982|Pedro|Projeto Horizonte' -or $texto -notmatch 'Requerente:') {
        throw 'A cópia não preservou o texto de controle ou não aplicou as substituições esperadas.'
    }
    Write-Output "Atualização 1.4.2 -> $($VersaoEsperada): instalação, preferências e anonimização verificadas."
} finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force
}
